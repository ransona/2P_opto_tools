function listener = startUdpGrabListener(localPort)
%STARTUDPGRABLISTENER One-way MATLAB control using siListen's .NET events.
% TOKEN GRAB or TOKEN NOWAIT <code>; no replies, evalc, or MATLAB timers.
if nargin < 1, localPort=5011; end
validateattributes(localPort,{'numeric'},{'scalar','integer','>=',1,'<=',65535});
assemblyPath='C:\Code\siListen\UDPWithEvents\UDPWithEvents.dll';
assert(isfile(assemblyPath),'Required dependency missing: %s',assemblyPath);
NET.addAssembly(assemblyPath);
receivedCount=0;
lastError='';
stopped=false;
receiver=UDPWithEvents.UDPWithEvents(int32(localPort));
% The legacy constructor binds Any. Replace its socket before receiving so
% this arbitrary-code endpoint is reachable only through loopback.
try
    originalSocket=receiver.Client;
    loopSocket=System.Net.Sockets.Socket( ...
        System.Net.Sockets.AddressFamily.InterNetwork, ...
        System.Net.Sockets.SocketType.Dgram, ...
        System.Net.Sockets.ProtocolType.Udp);
    originalSocket.Close();
    loopSocket.Bind(System.Net.IPEndPoint(System.Net.IPAddress.Loopback,int32(localPort)));
    receiver.Client=loopSocket;
    subscription=addlistener(receiver,'OnReceive',@receiveCommand);
    receiver.BeginReceive();
catch ME
    receiver.Close();
    rethrow(ME);
end
listener=struct('port',localPort,'receiver',receiver, ...
    'subscription',subscription,'stop',@stopListener, ...
    'status',@getStatus);
fprintf('One-way UDP event listener on 127.0.0.1:%d\n',localPort);

    function receiveCommand(~,data)
        % UDPWithEvents receives one datagram per BeginReceive call.
        % Rearm after every command, including rejected/failed commands.
        rearm=onCleanup(@nextReceive); %#ok<NASGU>
        receivedCount=receivedCount+1;
        try
            command=strtrim(char(int32(data)));
            split=regexp(command,'\s+','once');
            if isempty(split), return; end
            key=strtrim(fileread('C:\temp\mlkey.txt'));
            if ~strcmp(command(1:split-1),key), return; end
            lastError='';
            code=strtrim(command(split+1:end));
            if strcmpi(code,'GRAB')
                % Same direct event-callback path as siListener, without
                % its experiment/logging changes or GOGO protocol.
                global hSI
                assert(strcmpi(hSI.acqState,'idle'),'ScanImage must be idle before Grab.');
                global photoStimVolumeController
                if ~isempty(photoStimVolumeController) && isvalid(photoStimVolumeController)
                    assert(~photoStimVolumeController.armed, ...
                        'Stop raster stimulation before starting a new Grab.');
                    photoStimVolumeController.resetVolumeCounter();
                end
                hSI.startGrab;
            else
                match=regexp(code,'^NOWAIT\s+(.+)$','tokens','once','ignorecase');
                assert(~isempty(match),'Use GRAB or NOWAIT <code>.');
                evalin('base',match{1});
            end
        catch ME
            lastError=ME.getReport('basic','hyperlinks','off');
            fprintf(2,'UDP event command failed: %s\n',ME.getReport('basic','hyperlinks','off'));
        end
    end

    function s=getStatus()
        s=struct('receivedCount',receivedCount,'lastError',lastError);
    end

    function nextReceive()
        if ~stopped, receiver.BeginReceive(); end
    end

    function stopListener()
        stopped=true;
        delete(subscription);
        receiver.Close();
        fprintf('One-way UDP event listener stopped.\n');
    end
end
